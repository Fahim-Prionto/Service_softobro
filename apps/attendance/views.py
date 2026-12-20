from calendar import monthrange
from datetime import date, datetime, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.exports import xlsx_response
from apps.accounts.models import User
from apps.audit.services import log
from apps.notifications.services import notify_leave_decision

from .forms import (
    AttendanceCorrectionForm, AttendanceLocationForm, AttendanceSettingsForm,
    LeaveRequestForm, LeaveReviewForm,
)
from .models import AttendanceRecord, AttendanceSettings, LeaveRequest
from .services import attendance_for_users


def _day(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise Http404


def visible_attendance(user):
    return user.scope(
        AttendanceRecord.objects.select_related("user", "corrected_by"), "user")


@login_required
def attendance_dashboard(request):
    me, today = request.user, timezone.localdate()
    own = AttendanceRecord.objects.filter(user=me, date=today).first()
    if own:
        own._attendance_config = AttendanceSettings.load()
    people = list(me.visible_users().exclude(pk=me.pk).filter(is_active=True))
    states = attendance_for_users([person.pk for person in people], today)
    totals = {status: sum(1 for state in states.values() if state["status"] == status)
              for status in ("Present", "Late", "Absent", "Leave")}
    return render(request, "attendance/dashboard.html", {
        "today": today, "record": own, "team_totals": totals, "team_count": len(people),
    })


@login_required
def attendance_check_in(request):
    today = timezone.localdate()
    form = AttendanceLocationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if AttendanceRecord.objects.filter(user=request.user, date=today).exists():
            messages.error(request, _("You already have an attendance record for today."))
            return redirect("attendance_dashboard")
        try:
            with transaction.atomic():
                AttendanceRecord.objects.create(
                    user=request.user,
                    date=today,
                    check_in_at=timezone.now(),
                    check_in_lat=form.cleaned_data["lat"],
                    check_in_lng=form.cleaned_data["lng"],
                    check_in_accuracy=form.cleaned_data["accuracy"],
                )
        except IntegrityError:
            messages.error(request, _("You already have an attendance record for today."))
            return redirect("attendance_dashboard")
        return redirect("attendance_dashboard")
    return render(request, "attendance/check_in.html", {"form": form})


@login_required
def attendance_check_out(request, pk):
    day = timezone.localdate()
    record = get_object_or_404(visible_attendance(request.user), pk=pk)
    if record.user_id != request.user.pk:
        raise PermissionDenied
    if record.date != day or not record.is_open:
        messages.error(request, _("Only today's open attendance can be checked out."))
        return redirect("attendance_dashboard")
    form = AttendanceLocationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            record = AttendanceRecord.objects.select_for_update().get(pk=record.pk)
            if record.date != day or not record.is_open:
                messages.error(request, _("This attendance record is already closed."))
            else:
                checked_out_at = timezone.now()
                if checked_out_at <= record.check_in_at:
                    messages.error(request, _("Check-out time must be after check-in time."))
                    return render(request, "attendance/check_out.html", {
                        "form": form, "record": record,
                    })
                record.check_out_at = checked_out_at
                record.check_out_lat = form.cleaned_data["lat"]
                record.check_out_lng = form.cleaned_data["lng"]
                record.check_out_accuracy = form.cleaned_data["accuracy"]
                record.save(update_fields=[
                    "check_out_at", "check_out_lat", "check_out_lng", "check_out_accuracy",
                ])
                return redirect("attendance_dashboard")
    return render(request, "attendance/check_out.html", {"form": form, "record": record})


@login_required
def attendance_list(request):
    day = _day(request.GET.get("date") or timezone.localdate().isoformat())
    records = list(visible_attendance(request.user).filter(date=day).order_by("user__first_name"))
    config = AttendanceSettings.load()
    for record in records:
        record._attendance_config = config
    return render(request, "attendance/list.html", {"records": records, "day": day})


@login_required
def attendance_monthly_export(request):
    ym = request.GET.get("ym", "")
    try:
        year, month = (int(value) for value in ym.split("-", 1))
        if not 1 <= month <= 12 or not 2000 <= year <= 9999:
            raise ValueError
    except (TypeError, ValueError):
        today = timezone.localdate()
        year, month = today.year, today.month
        ym = f"{year:04d}-{month:02d}"
    else:
        ym = f"{year:04d}-{month:02d}"
    users = list(request.user.visible_users().order_by("role", "first_name", "last_name"))
    user_ids = [person.pk for person in users]
    day_count = monthrange(year, month)[1]
    start = date(year, month, 1)
    records = {
        (record.user_id, record.date): record
        for record in AttendanceRecord.objects.filter(
            user_id__in=user_ids, date__year=year, date__month=month)
    }
    leaves = list(LeaveRequest.objects.filter(
        user_id__in=user_ids, status=LeaveRequest.Status.APPROVED,
        date_from__lte=date(year, month, day_count), date_to__gte=start,
    ).values_list("user_id", "date_from", "date_to"))
    leave_days = set()
    for user_id, date_from, date_to in leaves:
        for day_number in range(max(start, date_from).day, min(date(year, month, day_count), date_to).day + 1):
            leave_days.add((user_id, date(year, month, day_number)))
    config = AttendanceSettings.load()
    summary = {person.pk: {"present": 0, "late": 0, "absent": 0, "leave": 0,
                          "hours": 0} for person in users}

    def rows():
        for offset in range(day_count):
            day = start + timedelta(days=offset)
            cutoff = timezone.make_aware(datetime.combine(day, config.work_start_time)
                                         + timedelta(minutes=config.late_after_minutes))
            for person in users:
                record = records.get((person.pk, day))
                if record:
                    late = timezone.localtime(record.check_in_at) > cutoff
                    status = "Late" if late else "Present"
                    summary[person.pk]["present"] += 1
                    summary[person.pk]["late"] += int(late)
                    hours = record.hours_worked
                    if hours is not None:
                        summary[person.pk]["hours"] += hours
                elif (person.pk, day) in leave_days:
                    status, late, hours = "Leave", False, ""
                    summary[person.pk]["leave"] += 1
                else:
                    status, late, hours = "Absent", False, ""
                    summary[person.pk]["absent"] += 1
                yield [
                    day, person.display_name, person.get_role_display(), status,
                    record.check_in_at if record else "",
                    record.check_out_at if record else "",
                    hours, "Yes" if late else "",
                    "Yes" if record and record.forgot_checkout else "",
                ]

    def summary_rows():
        for person in users:
            data = summary[person.pk]
            yield [
                person.display_name, person.get_role_display(), data["present"],
                data["late"], data["absent"], data["leave"], data["hours"],
            ]

    return xlsx_response(
        request, f"attendance-{ym}", [
            "Date", "Name", "Role", "Status", "Check-in", "Check-out",
            "Hours", "Late", "Forgot checkout",
        ], rows(), f"attendance for {ym}",
        extra_sheets=(("Summary", [
            "Name", "Role", "Days present", "Days late", "Days absent", "Days on leave", "Total hours",
        ], summary_rows()),),
        max_rows=100000,
    )


@login_required
def attendance_detail(request, pk):
    record = get_object_or_404(visible_attendance(request.user), pk=pk)
    record._attendance_config = AttendanceSettings.load()
    return render(request, "attendance/detail.html", {
        "record": record,
        "can_correct": (
            request.user.role != User.Role.DIV_MANAGER
            and request.user.can_manage(record.user)
        ),
    })


@login_required
def attendance_correct(request, pk):
    record = get_object_or_404(visible_attendance(request.user), pk=pk)
    if not request.user.can_manage(record.user):
        raise PermissionDenied
    original = {name: getattr(record, name) for name in ("check_in_at", "check_out_at")}
    form = AttendanceCorrectionForm(request.POST or None, instance=record)
    if request.method == "POST" and form.is_valid():
        changed = [name for name in ("check_in_at", "check_out_at")
                   if form.cleaned_data[name] != original[name]]
        if not changed:
            form.add_error(None, _("No attendance time was changed."))
        else:
            before = {name: str(original[name] or "") for name in changed}
            record = form.save(commit=False)
            record.correction_reason = form.cleaned_data["reason"]
            record.corrected_by = request.user
            record.corrected_at = timezone.now()
            record.save()
            log(
                request, "ATTENDANCE_CORRECT", record,
                f"Corrected attendance for {record.user.display_name} on {record.date}",
                reason=record.correction_reason,
                before=before,
                after={name: str(getattr(record, name) or "") for name in changed},
            )
            messages.success(request, _("Attendance corrected and recorded in the audit log."))
            return redirect("attendance_detail", pk=record.pk)
    return render(request, "attendance/correct.html", {"form": form, "record": record})


@login_required
def attendance_settings(request):
    if request.user.role != User.Role.SUPER_ADMIN:
        raise PermissionDenied
    config = AttendanceSettings.load()
    form = AttendanceSettingsForm(request.POST or None, instance=config)
    if request.method == "POST" and form.is_valid():
        config = form.save(commit=False)
        config.updated_by = request.user
        config.save()
        log(request, "ATTENDANCE_SETTINGS", config, "Updated attendance work start and late threshold",
            work_start_time=config.work_start_time.isoformat(), late_after_minutes=config.late_after_minutes)
        messages.success(request, _("Attendance settings saved."))
        return redirect("attendance_settings")
    return render(request, "attendance/settings.html", {"form": form})


@login_required
def leave_list(request):
    records = request.user.scope(
        LeaveRequest.objects.select_related("user", "reviewed_by"), "user")
    return render(request, "attendance/leave_list.html", {
        "leaves": records.order_by("-created_at"),
        "can_view_team": bool(request.user.creatable_roles()),
        "can_review": (
            request.user.role != User.Role.DIV_MANAGER
            and bool(request.user.creatable_roles())
        ),
    })


@login_required
def leave_request(request):
    form = LeaveRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        leave = form.save(commit=False)
        leave.user = request.user
        leave.save()
        log(request, "LEAVE_REQUEST", leave, f"Leave requested by {request.user.display_name}",
            date_from=leave.date_from.isoformat(), date_to=leave.date_to.isoformat(),
            leave_type=leave.leave_type)
        messages.success(request, _("Leave request submitted."))
        return redirect("leave_list")
    return render(request, "attendance/leave_form.html", {"form": form})


@login_required
@require_POST
def leave_review(request, pk):
    leave = get_object_or_404(
        request.user.scope(LeaveRequest.objects.select_related("user"), "user"), pk=pk)
    if not request.user.can_manage(leave.user):
        raise PermissionDenied
    form = LeaveReviewForm(request.POST)
    if form.is_valid() and leave.status == LeaveRequest.Status.PENDING:
        approved = form.cleaned_data["action"] == "approve"
        leave.status = LeaveRequest.Status.APPROVED if approved else LeaveRequest.Status.REJECTED
        leave.reviewed_by = request.user
        leave.reviewed_at = timezone.now()
        leave.review_note = form.cleaned_data["review_note"].strip()
        leave.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])
        log(request, "LEAVE_APPROVE" if approved else "LEAVE_REJECT", leave,
            f"{'Approved' if approved else 'Rejected'} leave for {leave.user.display_name}",
            reason=leave.review_note, date_from=leave.date_from.isoformat(),
            date_to=leave.date_to.isoformat())
        notify_leave_decision(leave.user, leave.pk, approved, "/attendance/leave/")
        messages.success(request, _("Leave decision saved."))
    elif not form.is_valid():
        for error in form.non_field_errors():
            messages.error(request, _(error))
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, _(error))
    else:
        messages.error(request, _("This leave request has already been reviewed."))
    return redirect(request.META.get("HTTP_REFERER") or "leave_list")
