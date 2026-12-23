from datetime import date, timedelta
from decimal import Decimal

import pyotp

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.views import LoginView
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.contrib.contenttypes.models import ContentType
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils import translation
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.clients.models import Client
from apps.followups.models import FollowUp
from apps.geo.models import District, Division, Upazila
from apps.performance.models import CommissionRecord, CommissionSettings, Sale, Target
from apps.performance.services import (
    DISTRICT_SALES_ALLOWANCES, DISTRICT_SALES_BASIC_SALARY, DIVISION_MANAGER_ALLOWANCES,
    DIVISION_MANAGER_BASIC_SALARY, district_sales_payroll, division_manager_payroll, month_actuals,
)
from apps.performance.utils import month_bounds, parse_ym
from apps.reports.models import DailyReport
from apps.visits.models import Visit
from apps.audit.services import log
from apps.attendance.models import AttendanceRecord
from apps.attendance.services import attendance_for_users
from .forms import (
    ProfilePreferencesForm, ProtectedAuthenticationForm, TwoFactorCodeForm, TwoFactorPolicyForm,
    UserCreateForm, UserEditForm,
)
from .models import (
    DeletionRequest, LoginLockout, TwoFactorSettings, User, invalidate_user_sessions,
)
from .two_factor import (
    consume_recovery_code, hash_recovery_codes, new_recovery_codes, new_secret,
    two_factor_system_enabled, verify_code,
)


def work_summary(me, today):
    pending = FollowUp.objects.filter(assigned_to=me, status=FollowUp.Status.PENDING)
    yesterday = today - timedelta(days=1)
    done = [DailyReport.Status.SUBMITTED, DailyReport.Status.APPROVED]
    return {
        "fu_overdue": pending.filter(due_date__lt=today).count(),
        "fu_today": pending.filter(due_date=today).count(),
        "report_today": DailyReport.objects.filter(user=me, date=today).first(),
        "missing_yesterday": (
            Visit.objects.filter(user=me, check_in_at__date=yesterday).exists()
            or AttendanceRecord.objects.filter(user=me, date=yesterday).exists()
        ) and not DailyReport.objects.filter(
            user=me, date=yesterday, status__in=done).exists(),
        "yesterday": yesterday,
        "sales_pending": me.scope(Sale.objects.filter(status=Sale.Status.PENDING), "user").exclude(user=me).count(),
        "to_review": me.scope(DailyReport.objects.filter(status=DailyReport.Status.SUBMITTED), "user")
                       .exclude(user=me).count(),
    }


def division_performance(year, month, user_ids=None, division_ids=None):
    start, end = month_bounds(year, month)
    divisions = list(
        Division.objects.filter(pk__in=division_ids) if division_ids is not None else Division.objects.all()
    )
    division_ids = [division.pk for division in divisions]
    metrics = {division_id: {
        "members": 0, "target": 0, "sales": 0, "deals": 0,
        "visits": 0, "followups": 0, "new_clients": 0, "reports": 0,
    } for division_id in division_ids}

    users = User.objects.filter(division_id__in=division_ids)
    if user_ids is not None:
        users = users.filter(pk__in=user_ids)
    for row in users.filter(is_active=True) \
            .values("division_id").annotate(total=Count("pk")):
        metrics[row["division_id"]]["members"] = row["total"]

    targets = Target.objects.filter(
        user__division_id__in=division_ids, year=year, month=month,
        metric=Target.Metric.REVENUE,
    )
    if user_ids is not None:
        targets = targets.filter(user_id__in=user_ids)
    for row in targets.values("user__division_id").annotate(total=Sum("value")):
        metrics[row["user__division_id"]]["target"] = row["total"]

    basis = CommissionSettings.objects.filter(pk=1).values_list("basis", flat=True).first()
    revenue_field = (
        "collected_amount"
        if basis == CommissionSettings.Basis.COLLECTED
        else "amount"
    )
    sales = Sale.objects.filter(
        user__division_id__in=division_ids, status=Sale.Status.APPROVED,
        sold_on__gte=start, sold_on__lt=end,
    )
    if user_ids is not None:
        sales = sales.filter(user_id__in=user_ids)
    for row in sales.values("user__division_id").annotate(
        total=Sum(revenue_field), deals=Count("pk"),
    ):
        values = metrics[row["user__division_id"]]
        values["sales"] = row["total"] or 0
        values["deals"] = row["deals"]

    visits = Visit.objects.filter(
        user__division_id__in=division_ids, check_out_at__isnull=False,
        check_in_at__date__gte=start, check_in_at__date__lt=end,
    )
    if user_ids is not None:
        visits = visits.filter(user_id__in=user_ids)
    for row in visits.values("user__division_id").annotate(total=Count("pk")):
        metrics[row["user__division_id"]]["visits"] = row["total"]

    followups = FollowUp.objects.filter(
        assigned_to__division_id__in=division_ids, status=FollowUp.Status.DONE,
        completed_at__date__gte=start, completed_at__date__lt=end,
    )
    if user_ids is not None:
        followups = followups.filter(assigned_to_id__in=user_ids)
    for row in followups.values("assigned_to__division_id").annotate(total=Count("pk")):
        metrics[row["assigned_to__division_id"]]["followups"] = row["total"]

    clients = Client.objects.filter(
        owner__division_id__in=division_ids, created_at__date__gte=start, created_at__date__lt=end,
    )
    if user_ids is not None:
        clients = clients.filter(owner_id__in=user_ids)
    for row in clients.values("owner__division_id").annotate(total=Count("pk")):
        metrics[row["owner__division_id"]]["new_clients"] = row["total"]

    reports = DailyReport.objects.filter(
        user__division_id__in=division_ids, date__gte=start, date__lt=end,
        status__in=(DailyReport.Status.SUBMITTED, DailyReport.Status.APPROVED),
    )
    if user_ids is not None:
        reports = reports.filter(user_id__in=user_ids)
    for row in reports.values("user__division_id").annotate(total=Count("pk")):
        metrics[row["user__division_id"]]["reports"] = row["total"]

    rows = []
    for division in divisions:
        values = metrics[division.pk]
        target = values["target"] or 0
        sales_total = values["sales"] or 0
        achievement = int(sales_total * 100 / target) if target else None
        rows.append({
            "division": division,
            **values,
            "achievement": achievement,
            "has_target": bool(target),
            "progress": min(achievement, 100) if achievement is not None else 0,
        })
    return rows


def _selected_option(queryset, value):
    try:
        pk = int(value)
    except (TypeError, ValueError):
        return None
    return queryset.filter(pk=pk).first()


def _dashboard_filters(user, base_users, request):
    if user.role == User.Role.SUPER_ADMIN:
        division_options = Division.objects.all()
        district_ids = set(District.objects.values_list("pk", flat=True))
        upazila_ids = set(Upazila.objects.values_list("pk", flat=True))
    else:
        division_ids = set(base_users.exclude(division_id=None).values_list("division_id", flat=True))
        division_ids.update(base_users.exclude(district_id=None).values_list("district__division_id", flat=True))
        division_ids.update(base_users.exclude(upazila_id=None).values_list("upazila__district__division_id", flat=True))
        division_ids.update(user.divisions_managed().values_list("pk", flat=True))
        division_options = Division.objects.filter(pk__in=division_ids)
        district_ids = set(base_users.exclude(district_id=None).values_list("district_id", flat=True))
        district_ids.update(base_users.exclude(upazila_id=None).values_list("upazila__district_id", flat=True))
        upazila_ids = set(base_users.exclude(upazila_id=None).values_list("upazila_id", flat=True))
        upazila_ids.update(
            user.visible_users().values_list("assigned_upazilas__pk", flat=True).exclude(
                assigned_upazilas__pk=None
            )
        )

    selected_division = _selected_option(division_options, request.GET.get("division"))
    district_options = District.objects.filter(pk__in=district_ids)
    if selected_division:
        district_options = district_options.filter(division=selected_division)
    selected_district = _selected_option(district_options, request.GET.get("district"))

    upazila_options = Upazila.objects.filter(pk__in=upazila_ids)
    if selected_district:
        upazila_options = upazila_options.filter(district=selected_district)
    elif selected_division:
        upazila_options = upazila_options.filter(district__division=selected_division)
    selected_upazila = _selected_option(upazila_options, request.GET.get("upazila"))

    filtered_users = base_users
    if selected_division:
        filtered_users = filtered_users.filter(
            Q(division=selected_division)
            | Q(district__division=selected_division)
            | Q(upazila__district__division=selected_division)
            | Q(assigned_upazilas__district__division=selected_division)
        )
    if selected_district:
        filtered_users = filtered_users.filter(
            Q(district=selected_district) | Q(upazila__district=selected_district)
            | Q(assigned_upazilas__district=selected_district)
        )
    if selected_upazila:
        filtered_users = filtered_users.filter(
            Q(upazila=selected_upazila) | Q(assigned_upazilas=selected_upazila)
        )

    roles = [(value, label) for value, label in User.Role.choices
             if value != User.Role.DIGITAL_MARKETER
             and (user.role == User.Role.SUPER_ADMIN or value != User.Role.SUPER_ADMIN)]
    selected_role = request.GET.get("role", "")
    if selected_role not in {value for value, _ in roles}:
        selected_role = ""
    if selected_role:
        filtered_users = filtered_users.filter(role=selected_role)

    employee_options = filtered_users.select_related(
        "division", "district", "upazila__district"
    ).distinct().order_by("first_name", "last_name", "username")
    selected_employee = _selected_option(employee_options, request.GET.get("employee"))
    if selected_employee:
        filtered_users = filtered_users.filter(pk=selected_employee.pk)
    return {
        "users": filtered_users.select_related("division", "district", "upazila__district").distinct(),
        "division_options": division_options.order_by("name_en"),
        "district_options": district_options.order_by("name_en"),
        "upazila_options": upazila_options.order_by("name_en"),
        "employee_options": employee_options,
        "roles": roles,
        "selected_division": selected_division,
        "selected_district": selected_district,
        "selected_upazila": selected_upazila,
        "selected_role": selected_role,
        "selected_employee": selected_employee,
    }


def _employee_performance(users, year, month):
    users = list(users)
    ids = [member.pk for member in users]
    if not ids:
        return []
    actuals = month_actuals(ids, year, month)
    targets = {
        (target.user_id, target.metric): target.value
        for target in Target.objects.filter(user_id__in=ids, year=year, month=month)
    }
    commissions = dict(CommissionRecord.objects.filter(
        user_id__in=ids, year=year, month=month
    ).values_list("user_id", "total"))
    rows = []
    for member in users:
        values = actuals[member.pk]
        target = targets.get((member.pk, Target.Metric.REVENUE)) or 0
        sales = values[Target.Metric.REVENUE] or 0
        achievement = int(sales * 100 / target) if target else None
        rows.append({
            "user": member,
            "sales": sales,
            "target": target,
            "achievement": achievement,
            "progress": min(achievement, 100) if achievement is not None else 0,
            "visits": values[Target.Metric.VISITS],
            "followups": values[Target.Metric.FOLLOWUPS],
            "new_clients": values[Target.Metric.NEW_CLIENTS],
            "commission": commissions.get(member.pk, 0),
        })
    rows.sort(key=lambda row: (
        row["achievement"] is not None, row["achievement"] or 0, row["sales"]
    ), reverse=True)
    return rows


def _district_performance(employee_rows):
    groups = {}
    for row in employee_rows:
        member = row["user"]
        district = member.district or (member.upazila.district if member.upazila_id else None)
        if not district:
            continue
        values = groups.setdefault(district.pk, {
            "district": district, "members": 0, "target": 0, "sales": 0,
            "visits": 0, "followups": 0, "new_clients": 0,
        })
        values["members"] += int(member.is_active)
        for key in ("target", "sales", "visits", "followups", "new_clients"):
            values[key] += row[key]
    rows = list(groups.values())
    for row in rows:
        row["achievement"] = int(row["sales"] * 100 / row["target"]) if row["target"] else None
        row["progress"] = min(row["achievement"], 100) if row["achievement"] is not None else 0
    return sorted(rows, key=lambda row: row["district"].name_en)


@login_required
def dashboard(request):
    me = request.user
    if me.role == User.Role.DIGITAL_MARKETER:
        return redirect("crm_dashboard")
    today = timezone.localdate()
    year, month = parse_ym(request.GET.get("ym")) or (today.year, today.month)
    ym = f"{year}-{month:02d}"
    if me.role == User.Role.DISTRICT_SALES:
        return _district_sales_dashboard(request, me, today, year, month, ym)
    if me.role == User.Role.DIV_MANAGER:
        return _division_manager_dashboard(request, me, today, year, month, ym)
    team = me.visible_users().exclude(pk=me.pk).exclude(role=User.Role.DIGITAL_MARKETER)
    counts = [(label, team.filter(role=value).count()) for value, label in User.Role.choices
              if value != User.Role.SUPER_ADMIN]
    base_users = me.visible_users().exclude(role=User.Role.DIGITAL_MARKETER).distinct()
    filters = _dashboard_filters(me, base_users, request)
    performance_users = list(filters["users"])
    performance_ids = [member.pk for member in performance_users]
    employee_rows = _employee_performance(performance_users, year, month)
    division_ids = None
    if filters["selected_division"]:
        division_ids = {filters["selected_division"].pk}
    if filters["selected_district"]:
        division_ids = {filters["selected_district"].division_id}
    if filters["selected_upazila"]:
        division_ids = {filters["selected_upazila"].district.division_id}
    if division_ids is None and (filters["selected_role"] or filters["selected_employee"]):
        division_ids = {member.division_id for member in performance_users if member.division_id}
    division_rows = division_performance(year, month, performance_ids, division_ids) \
        if me.role == User.Role.SUPER_ADMIN else []
    district_rows = _district_performance(employee_rows) if me.creatable_roles() else []
    start, end = month_bounds(year, month)
    performance = {
        key: sum(row[key] for row in employee_rows)
        for key in ("sales", "target", "visits", "followups", "new_clients")
    }
    performance["achievement"] = (
        int(performance["sales"] * 100 / performance["target"])
        if performance["target"] else None
    )
    performance["active_employees"] = sum(member.is_active for member in performance_users)
    performance["pending_sales"] = Sale.objects.filter(
        user_id__in=performance_ids, status=Sale.Status.PENDING,
        sold_on__gte=start, sold_on__lt=end,
    ).count()
    pending_followups = FollowUp.objects.filter(
        assigned_to_id__in=performance_ids, status=FollowUp.Status.PENDING
    )
    performance["followups_due"] = pending_followups.filter(due_date=today).count()
    performance["followups_overdue"] = pending_followups.filter(due_date__lt=today).count()
    commission_rows = CommissionRecord.objects.filter(
        user_id__in=performance_ids, year=year, month=month
    )
    performance["commission"] = commission_rows.aggregate(total=Sum("total"))["total"] or 0
    performance["commission_unpaid"] = commission_rows.filter(
        status=CommissionRecord.Status.CALCULATED
    ).aggregate(total=Sum("total"))["total"] or 0
    visits = me.scope(Visit.objects.all(), "user")
    attendance = attendance_for_users([me.pk], today)[me.pk]
    team_attendance = attendance_for_users(team.values_list("pk", flat=True), today)
    team_attendance_counts = {
        status: sum(1 for item in team_attendance.values() if item["status"] == status)
        for status in ("Present", "Late", "Absent", "Leave")
    }
    summary = work_summary(me, today)
    minimum_achievement = CommissionSettings.load().minimum_achievement_pct
    has_low_division = any(
        row["achievement"] is not None
        and row["achievement"] < minimum_achievement
        for row in division_rows
    )
    return render(request, "accounts/dashboard.html", {
        "today": today,
        "counts": counts, "total": team.count(),
        "my_visits_today": Visit.objects.filter(user=me, check_in_at__date=today).count(),
        "team_visits_today": visits.filter(check_in_at__date=today).count(),
        "clients": me.scope(Client.objects.all(), "owner").count(),
        "open_visit": Visit.objects.filter(user=me, check_out_at__isnull=True).first(),
        "today_attendance": attendance,
        "team_attendance": team_attendance_counts,
        "division_rows": division_rows, "division_ym": ym, "performance_ym": ym,
        "performance": performance, "employee_rows": employee_rows, "district_rows": district_rows,
        "minimum_achievement": minimum_achievement,
        "commission_settings": CommissionSettings.load(),
        "has_attention": bool(
            summary["fu_overdue"] or summary["sales_pending"] or summary["to_review"]
            or team_attendance_counts["Absent"] or has_low_division
        ),
        **filters,
        **summary})


def _district_sales_dashboard(request, me, today, year, month, ym):
    start, end = month_bounds(year, month)
    actuals = month_actuals([me.pk], year, month)[me.pk]
    target = Target.objects.filter(
        user=me, metric=Target.Metric.REVENUE, year=year, month=month,
    ).values_list("value", flat=True).first()
    sales = actuals[Target.Metric.REVENUE]
    settings = CommissionSettings.load()
    payroll = district_sales_payroll(sales, target, settings)

    month_visits = Visit.objects.filter(
        user=me, check_in_at__date__gte=start, check_in_at__date__lt=end,
    )
    pending_followups = FollowUp.objects.filter(
        assigned_to=me, status=FollowUp.Status.PENDING,
    )
    followup_rows = list(pending_followups.select_related("client").order_by("due_date")[:2])
    for followup in followup_rows:
        followup.dashboard_status = (
            "Overdue" if followup.due_date < today
            else "Today" if followup.due_date == today
            else "Upcoming"
        )

    attendance = attendance_for_users([me.pk], today)[me.pk]
    return render(request, "accounts/district_sales_dashboard.html", {
        "ym": ym,
        "target": target,
        "sales": sales,
        "achievement": payroll["achievement"],
        "minimum_achievement": settings.minimum_achievement_pct,
        "commission_rate": settings.sales_commission_pct,
        "commission": payroll["commission"],
        "commission_eligible": payroll["eligible"],
        "salary_basic": DISTRICT_SALES_BASIC_SALARY,
        "salary_allowances": DISTRICT_SALES_ALLOWANCES,
        "salary_earned": payroll["earned_salary"],
        "visits_today": month_visits.filter(check_in_at__date=today).count(),
        "visits_month": month_visits.count(),
        "recent_visits": month_visits.select_related("client").prefetch_related("photos")[:2],
        "new_clients_today": Client.objects.filter(
            owner=me, created_at__date=today,
        ).count(),
        "new_clients_month": Client.objects.filter(
            owner=me, created_at__date__gte=start, created_at__date__lt=end,
        ).count(),
        "followups_overdue": pending_followups.filter(due_date__lt=today).count(),
        "followups_today": pending_followups.filter(due_date=today).count(),
        "followups_upcoming": pending_followups.filter(due_date__gt=today).count(),
        "followups_done": FollowUp.objects.filter(
            assigned_to=me, status=FollowUp.Status.DONE,
            completed_at__date__gte=start, completed_at__date__lt=end,
        ).count(),
        "recent_followups": followup_rows,
        "today_attendance": attendance,
        "today": today,
    })


def _division_manager_dashboard(request, manager, today, year, month, ym):
    start, end = month_bounds(year, month)
    members = list(manager.visible_users().select_related(
        "reports_to", "division", "district", "upazila__district",
    ).order_by("first_name", "last_name", "username"))
    member_ids = [member.pk for member in members]
    actuals = month_actuals(member_ids, year, month)
    targets = dict(Target.objects.filter(
        user_id__in=member_ids, metric=Target.Metric.REVENUE, year=year, month=month,
    ).values_list("user_id", "value"))
    cfg = CommissionSettings.load()

    active_members = [member for member in members if member.is_active and member.pk != manager.pk]
    team_ids = [member.pk for member in active_members]
    total_sales = sum((actuals[member_id]["REVENUE"] for member_id in member_ids), Decimal("0.00"))
    manager_payroll = division_manager_payroll(total_sales, targets.get(manager.pk), cfg)
    manager_target = targets.get(manager.pk)

    leaders = [
        member for member in active_members
        if member.role == User.Role.DIV_SALES and member.reports_to_id == manager.pk
    ]
    district_salespeople = [
        member for member in active_members if member.role == User.Role.DISTRICT_SALES
    ]
    direct_dso_counts = dict(User.objects.filter(
        role=User.Role.DISTRICT_SALES, is_active=True,
        reports_to_id__in=[leader.pk for leader in leaders],
    ).values_list("reports_to_id").annotate(total=Count("pk")))

    def progress_row(member):
        sales = actuals[member.pk]["REVENUE"]
        target = targets.get(member.pk)
        achievement = sales * 100 / target if target else None
        return {
            "user": member,
            "district": member.district or (
                member.upazila.district if member.upazila_id else None
            ),
            "sales": sales,
            "target": target,
            "visits": actuals[member.pk]["VISITS"],
            "achievement": achievement,
            "progress": min(max(achievement, Decimal("0")), Decimal("100")) if achievement is not None else 0,
            "dso_count": direct_dso_counts.get(member.pk, 0),
        }

    leader_rows = [progress_row(leader) for leader in leaders]
    leader_rows.sort(key=lambda row: (
        row["achievement"] is not None, row["achievement"] or Decimal("0")
    ), reverse=True)
    all_dso_rows = [progress_row(employee) for employee in district_salespeople]
    below_threshold = [
        row for row in all_dso_rows
        if row["achievement"] is not None and row["achievement"] < cfg.minimum_achievement_pct
    ]
    below_threshold.sort(key=lambda row: row["achievement"])
    dso_rows = list(all_dso_rows)
    selected_leader_id = request.GET.get("leader", "")
    if selected_leader_id.isdigit() and any(
            str(leader.pk) == selected_leader_id for leader in leaders):
        dso_rows = [row for row in dso_rows if str(row["user"].reports_to_id) == selected_leader_id]
    else:
        selected_leader_id = ""
    sort_by = request.GET.get("sort", "achievement")
    if sort_by == "name":
        dso_rows.sort(key=lambda row: row["user"].display_name.lower())
    elif sort_by == "achievement_desc":
        dso_rows.sort(key=lambda row: (
            row["achievement"] is None, -(row["achievement"] or Decimal("0"))))
    else:
        sort_by = "achievement"
        dso_rows.sort(key=lambda row: (
            row["achievement"] is None, row["achievement"] or Decimal("0")))
    below_only = request.GET.get("below") == "1"
    if below_only:
        dso_rows = [
            row for row in dso_rows
            if row["achievement"] is not None
            and row["achievement"] < cfg.minimum_achievement_pct
        ]
    team_attendance = attendance_for_users(team_ids, today)
    checked_in = sum(item["status"] in ("Present", "Late") for item in team_attendance.values())
    warning_threshold = max(cfg.minimum_achievement_pct - Decimal("10"), Decimal("0"))
    pending_followups = FollowUp.objects.filter(
        assigned_to_id__in=member_ids, status=FollowUp.Status.PENDING,
    )
    overdue_by_user = dict(
        pending_followups.filter(due_date__lt=today)
        .values("assigned_to_id").annotate(total=Count("pk"))
        .values_list("assigned_to_id", "total")
    )
    done_by_user = dict(FollowUp.objects.filter(
        assigned_to_id__in=team_ids, status=FollowUp.Status.DONE,
        completed_at__date__gte=start, completed_at__date__lt=end,
    ).values("assigned_to_id").annotate(total=Count("pk")).values_list("assigned_to_id", "total"))
    attendance_counts = {
        status: sum(1 for item in team_attendance.values() if item["status"] == status)
        for status in ("Present", "Late", "Absent", "Leave")
    }
    for row in dso_rows:
        employee_id = row["user"].pk
        row["attendance"] = team_attendance.get(employee_id, {}).get("status", "Absent")
        row["followups_overdue"] = overdue_by_user.get(employee_id, 0)
        row["followups_done"] = done_by_user.get(employee_id, 0)
    today_attendance = attendance_for_users([manager.pk], today)[manager.pk]
    return render(request, "accounts/division_manager_dashboard.html", {
        "manager": manager,
        "today_attendance": today_attendance,
        "ym": ym,
        "month_date": date(year, month, 1),
        "team_count": len(team_ids),
        "checked_in": checked_in,
        "attendance_counts": attendance_counts,
        "sales": total_sales,
        "target": manager_target,
        "achievement": manager_payroll["achievement"],
        "progress": min(max(manager_payroll["achievement"], Decimal("0")), Decimal("100"))
        if manager_payroll["achievement"] is not None else 0,
        "salary_basic": DIVISION_MANAGER_BASIC_SALARY,
        "salary_allowances": DIVISION_MANAGER_ALLOWANCES,
        "salary_earned": manager_payroll["earned_salary"],
        "commission": manager_payroll["commission"],
        "commission_eligible": manager_payroll["eligible"],
        "commission_rate": cfg.div_manager_commission_pct,
        "minimum_achievement": cfg.minimum_achievement_pct,
        "warning_threshold": warning_threshold,
        "visit_count": sum(actuals[member_id]["VISITS"] for member_id in member_ids),
        "leader_rows": leader_rows,
        "leaders": leaders,
        "dso_rows": dso_rows,
        "selected_leader_id": selected_leader_id,
        "sort_by": sort_by,
        "below_only": below_only,
        "attendance_by_user": team_attendance,
        "overdue_by_user": overdue_by_user,
        "done_by_user": done_by_user,
        "below_threshold": below_threshold,
        "below_threshold_count": len(below_threshold),
        "followups_overdue": pending_followups.filter(due_date__lt=today).count(),
        "followups_done": FollowUp.objects.filter(
            assigned_to_id__in=member_ids, status=FollowUp.Status.DONE,
            completed_at__date__gte=start, completed_at__date__lt=end,
        ).count(),
    })


@login_required
def profile(request):
    form = ProfilePreferencesForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        language = form.cleaned_data["language"]
        request.session["django_language"] = language
        translation.activate(language)
        log(request, "PROFILE_PREFERENCES", request.user, "Updated language and SMS preferences",
            language=language, sms_enabled=request.user.sms_enabled)
        messages.success(request, _("Preferences saved."))
        return redirect("profile")
    return render(request, "accounts/profile.html", {
        "u": request.user,
        "form": form,
        "two_factor_system_enabled": two_factor_system_enabled(),
    })


@require_POST
def language_switch(request):
    language = request.POST.get("language")
    if language not in ("en", "bn"):
        raise Http404
    request.session["django_language"] = language
    translation.activate(language)
    if request.user.is_authenticated and request.user.language != language:
        request.user.language = language
        request.user.save(update_fields=["language"])
    destination = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(destination, allowed_hosts={request.get_host()}):
        destination = reverse("dashboard") if request.user.is_authenticated else reverse("login")
    return redirect(destination)


@login_required
def user_list(request):
    qs = (request.user.visible_users().exclude(pk=request.user.pk)
          .select_related("reports_to", "division", "district", "upazila")
          .prefetch_related("assigned_upazilas", "managed_divisions").order_by("role", "first_name"))
    q, role, status = (request.GET.get(k, "") for k in ("q", "role", "status"))
    if q:
        qs = qs.filter(Q(first_name__icontains=q) | Q(last_name__icontains=q) | Q(phone__icontains=q))
    if role:
        qs = qs.filter(role=role)
    if status:
        qs = qs.filter(is_active=(status == "active"))
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(request, "accounts/user_list.html", {
        "page": page, "q": q, "role": role, "status": status, "roles": User.Role.choices})


@login_required
def user_create(request):
    if not request.user.creatable_roles():
        raise PermissionDenied
    initial = {"role": request.GET.get("role")} if request.method == "GET" else None
    form = UserCreateForm(request.POST or None, request.FILES or None, creator=request.user,
                          initial=initial)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        log(request, "USER_CREATE", user, f"Created {user.display_name} ({user.get_role_display()})",
            reports_to=user.reports_to.display_name, area=user.area_display)
        messages.success(request, _("%(name)s (%(role)s) created.") % {
            "name": user.display_name, "role": user.get_role_display()})
        return redirect("user_list")
    return render(request, "accounts/user_form.html", {
        "form": form, "title": _("Add team member"), "multipart": True})


@login_required
def user_edit(request, pk):
    target = get_object_or_404(User, pk=pk)
    if not request.user.can_manage(target):
        raise PermissionDenied
    form = UserEditForm(request.POST or None, request.FILES or None, instance=target)
    if request.method == "POST" and form.is_valid():
        changed = [f for f in form.changed_data if f != "new_password"]
        reset = "new_password" in form.changed_data
        form.save()
        log(request, "USER_EDIT", target, f"Edited {target.display_name}", fields=changed, password_reset=reset)
        messages.success(request, _("Saved."))
        return redirect("user_list")
    return render(request, "accounts/user_form.html", {
        "form": form, "title": _("Edit %(name)s") % {"name": target.display_name},
        "multipart": True, "target": target})


@login_required
@require_POST
def user_toggle(request, pk):
    target = get_object_or_404(User, pk=pk)
    if not request.user.can_manage(target):
        raise PermissionDenied
    if target.is_active and request.user.role != User.Role.SUPER_ADMIN:
        content_type = ContentType.objects.get_for_model(target)
        existing = DeletionRequest.objects.filter(
            requester=request.user,
            target_content_type=content_type,
            target_object_id=str(target.pk),
            status=DeletionRequest.Status.PENDING,
        ).exists()
        if existing:
            messages.warning(request, _("A deletion approval request is already pending for %(name)s.") % {
                "name": target.display_name})
        else:
            DeletionRequest.objects.create(
                requester=request.user,
                target_content_type=content_type,
                target_object_id=str(target.pk),
                target_label=f"{target.display_name} ({target.get_role_display()}, {target.phone})",
                reason=request.POST.get("reason", "").strip(),
            )
            from apps.notifications.services import notify
            for admin in User.objects.filter(role=User.Role.SUPER_ADMIN, is_active=True):
                notify(
                    admin,
                    "deletion_approval",
                    _("Deletion approval requested"),
                    _("%(name)s requested deletion of %(target)s.") % {
                        "name": request.user.display_name,
                        "target": target.display_name,
                    },
                    reverse("deletion_requests"),
                    f"deletion-request:{request.user.pk}:{content_type.pk}:{target.pk}",
                )
            log(request, "DELETION_REQUEST", target,
                f"{request.user.display_name} requested deletion of {target.display_name}",
                reason=request.POST.get("reason", "").strip())
            messages.success(request, _("Deletion request submitted for Super Admin approval."))
        return redirect("user_list")
    target.is_active = not target.is_active
    target.save(update_fields=["is_active"])
    log(request, "USER_ACTIVATE" if target.is_active else "USER_DEACTIVATE", target, f"{'Activated' if target.is_active else 'Deactivated'} {target.display_name}")
    messages.success(request, _("%(name)s %(action)s.") % {
        "name": target.display_name, "action": _("activated") if target.is_active else _("deactivated")})
    return redirect("user_list")


@login_required
def parents(request):
    """Valid managers for a role (used by the create form)."""
    role = request.GET.get("role", "")
    if role not in [r.value for r in request.user.creatable_roles()]:
        return JsonResponse([], safe=False)
    qs = request.user.valid_parents_for(role).select_related("division").prefetch_related(
        "assigned_upazilas", "managed_divisions")
    return JsonResponse([{"id": u.id, "label": f"{u.display_name} - {u.get_role_display()} ({u.area_display})"}
                         for u in qs], safe=False)


@login_required
def locked_accounts(request):
    if request.user.role != User.Role.SUPER_ADMIN:
        raise PermissionDenied
    locks = LoginLockout.objects.filter(locked_until__gt=timezone.now()).order_by("-locked_until")
    return render(request, "accounts/locked_accounts.html", {"locks": locks})


@login_required
@require_POST
def unlock_account(request, pk):
    if request.user.role != User.Role.SUPER_ADMIN:
        raise PermissionDenied
    lock = get_object_or_404(LoginLockout, pk=pk, locked_until__gt=timezone.now())
    lock.failed_attempts = 0
    lock.locked_until = None
    lock.save(update_fields=["failed_attempts", "locked_until", "updated_at"])
    log(request, "LOGIN_UNLOCKED", lock, f"Unlocked login for {lock.username}",
        username=lock.username)
    messages.success(request, _("Login unlocked for %(username)s.") % {"username": lock.username})
    return redirect("locked_accounts")


@login_required
def deletion_requests(request):
    if request.user.role != User.Role.SUPER_ADMIN:
        raise PermissionDenied
    status = request.GET.get("status", DeletionRequest.Status.PENDING)
    if status not in DeletionRequest.Status.values:
        status = DeletionRequest.Status.PENDING
    requests = DeletionRequest.objects.filter(status=status).select_related(
        "requester", "reviewed_by", "target_content_type")
    page = Paginator(requests, 25).get_page(request.GET.get("page"))
    return render(request, "accounts/deletion_requests.html", {
        "page": page,
        "status": status,
        "statuses": DeletionRequest.Status.choices,
    })


@login_required
@require_POST
def deletion_request_decide(request, pk):
    if request.user.role != User.Role.SUPER_ADMIN:
        raise PermissionDenied
    deletion_request = get_object_or_404(DeletionRequest, pk=pk)
    action = request.POST.get("action")
    if action not in ("approve", "reject"):
        raise Http404
    if deletion_request.status != DeletionRequest.Status.PENDING:
        messages.warning(request, _("This deletion request has already been reviewed."))
        return redirect("deletion_requests")
    if action == "approve":
        try:
            with transaction.atomic():
                approved = deletion_request.approve(request.user)
        except ProtectedError:
            approved = False
            messages.error(request, _("This record cannot be deleted because other records depend on it."))
            return redirect("deletion_requests")
        if approved:
            log(request, "DELETION_APPROVED", deletion_request,
                f"Approved deletion of {deletion_request.target_label}")
            from apps.notifications.services import notify
            notify(
                deletion_request.requester,
                "deletion_approved",
                _("Deletion approved"),
                _("Your deletion request for %(target)s was approved.") % {
                    "target": deletion_request.target_label},
                reverse("user_list"),
                f"deletion-approved:{deletion_request.pk}",
            )
            messages.success(request, _("Deletion approved and completed."))
    else:
        if deletion_request.reject(request.user, request.POST.get("review_note", "").strip()):
            log(request, "DELETION_REJECTED", deletion_request,
                f"Rejected deletion of {deletion_request.target_label}",
                note=deletion_request.review_note)
            from apps.notifications.services import notify
            notify(
                deletion_request.requester,
                "deletion_rejected",
                _("Deletion rejected"),
                _("Your deletion request for %(target)s was rejected.") % {
                    "target": deletion_request.target_label},
                reverse("user_list"),
                f"deletion-rejected:{deletion_request.pk}",
            )
            messages.success(request, _("Deletion request rejected."))
    return redirect("deletion_requests")


class ProtectedLoginView(LoginView):
    template_name = "accounts/login.html"
    redirect_authenticated_user = True
    authentication_form = ProtectedAuthenticationForm

    def form_valid(self, form):
        response = super().form_valid(form)
        user = form.get_user()
        if (not user.must_change_password and two_factor_system_enabled()
                and (user.requires_two_factor or user.two_factor_enabled)):
            self.request.session["two_factor_verified"] = False
            destination = self.get_success_url()
            if url_has_allowed_host_and_scheme(destination, allowed_hosts={self.request.get_host()}):
                self.request.session["two_factor_next"] = destination
            return redirect("two_factor_setup" if not user.two_factor_enabled else "two_factor_verify")
        return response


@login_required
def two_factor_setup(request):
    user = request.user
    if not two_factor_system_enabled():
        return redirect("dashboard")
    if user.two_factor_enabled:
        return redirect("dashboard")
    if not user.totp_secret:
        user.totp_secret = new_secret()
        user.save(update_fields=["totp_secret"])
    form = TwoFactorCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if verify_code(user.totp_secret, form.cleaned_data["code"]):
            codes = new_recovery_codes()
            user.totp_recovery_codes = hash_recovery_codes(codes)
            user.two_factor_enabled = True
            user.save(update_fields=["totp_recovery_codes", "two_factor_enabled"])
            request.session["two_factor_verified"] = True
            log(request, "TWO_FACTOR_ENABLED", user, "Enabled authenticator-based two-factor login")
            return render(request, "accounts/two_factor_recovery.html", {"codes": codes})
        log(request, "TWO_FACTOR_FAILED", user, "Invalid authenticator code during setup")
        form.add_error("code", _("Invalid code. Try again."))
    return render(request, "accounts/two_factor_setup.html", {
        "form": form,
        "provisioning_uri": pyotp.TOTP(user.totp_secret).provisioning_uri(
            name=user.phone, issuer_name="Service Management"),
    })


@login_required
def two_factor_qr(request):
    if (not two_factor_system_enabled() or not request.user.totp_secret
            or request.user.two_factor_enabled):
        raise Http404
    import qrcode
    from qrcode.image.svg import SvgPathImage
    from io import BytesIO
    uri = pyotp.TOTP(request.user.totp_secret).provisioning_uri(
        name=request.user.phone, issuer_name="Service Management")
    image = qrcode.make(uri, image_factory=SvgPathImage)
    stream = BytesIO()
    image.save(stream)
    response = HttpResponse(stream.getvalue(), content_type="image/svg+xml")
    response["Cache-Control"] = "no-store"
    return response


@login_required
def two_factor_verify(request):
    user = request.user
    if not two_factor_system_enabled():
        return redirect("dashboard")
    if not user.two_factor_enabled:
        return redirect("two_factor_setup" if user.requires_two_factor else "dashboard")
    form = TwoFactorCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        code = form.cleaned_data["code"]
        recovery_used = False
        valid = verify_code(user.totp_secret, code)
        if not valid:
            recovery_used = consume_recovery_code(user, code)
            valid = recovery_used
        if valid:
            username_form = ProtectedAuthenticationForm(
                request, data={"username": user.username})
            username, ip = username_form._identity()
            LoginLockout.objects.filter(username=username, ip_address=ip).delete()
            request.session["two_factor_verified"] = True
            if recovery_used:
                log(request, "TWO_FACTOR_RECOVERY_USED", user, "Used a one-time two-factor recovery code")
            destination = request.session.pop("two_factor_next", "")
            if not url_has_allowed_host_and_scheme(destination, allowed_hosts={request.get_host()}):
                destination = reverse("dashboard")
            return redirect(destination)
        log(request, "TWO_FACTOR_FAILED", user, "Invalid authenticator or recovery code")
        username_form = ProtectedAuthenticationForm(request, data={"username": user.username})
        username, ip = username_form._identity()
        lockout = username_form._record_failure(username, ip)
        if lockout.is_locked:
            logout(request)
            messages.error(request, _("Too many attempts. Try again later."))
            return redirect("login")
        form.add_error("code", _("Invalid code. Try again."))
    return render(request, "accounts/two_factor_verify.html", {"form": form})


@login_required
@require_POST
def two_factor_disable(request):
    user = request.user
    if user.requires_two_factor:
        raise PermissionDenied
    if user.two_factor_enabled:
        user.totp_secret = ""
        user.totp_recovery_codes = []
        user.two_factor_enabled = False
        user.save(update_fields=["totp_secret", "totp_recovery_codes", "two_factor_enabled"])
        log(request, "TWO_FACTOR_DISABLED", user, "Disabled two-factor login")
    request.session["two_factor_verified"] = False
    messages.success(request, _("Two-factor login disabled."))
    return redirect("profile")


@login_required
def two_factor_settings(request):
    if request.user.role != User.Role.SUPER_ADMIN:
        raise PermissionDenied
    config = TwoFactorSettings.load()
    action = request.POST.get("action") if request.method == "POST" else None
    if action == "toggle":
        config.enabled = not config.enabled
        config.updated_by = request.user
        config.save()
        state = _("enabled") if config.enabled else _("disabled")
        log(request, "TWO_FACTOR_SYSTEM_TOGGLED", config,
            f"Two-factor authentication {state}", enabled=config.enabled)
        messages.success(
            request,
            _("Two-factor authentication is now %(state)s.") % {"state": state},
        )
        return redirect("two_factor_settings")
    editing = action in {"edit", "save"}
    form_data = request.POST if action == "save" else None
    form = TwoFactorPolicyForm(form_data, instance=config)
    for field in form.fields.values():
        field.disabled = not editing
    if action == "save" and form.is_valid():
        config.required_roles = form.cleaned_data["required_roles"]
        config.updated_by = request.user
        config.save()
        log(request, "TWO_FACTOR_POLICY", config, "Updated roles that require two-factor login",
            required_roles=config.required_roles)
        messages.success(request, _("Two-factor policy saved."))
        return redirect("two_factor_settings")
    users = User.objects.filter(is_active=True).exclude(pk=request.user.pk).order_by("role", "first_name")
    return render(request, "accounts/two_factor_settings.html", {
        "form": form, "users": users, "editing": editing,
    })


@login_required
@require_POST
def two_factor_reset(request, pk):
    if request.user.role != User.Role.SUPER_ADMIN:
        raise PermissionDenied
    target = get_object_or_404(User, pk=pk)
    if target.pk == request.user.pk:
        raise PermissionDenied
    target.totp_secret = ""
    target.totp_recovery_codes = []
    target.two_factor_enabled = False
    target.save(update_fields=["totp_secret", "totp_recovery_codes", "two_factor_enabled"])
    invalidate_user_sessions(target.pk)
    log(request, "TWO_FACTOR_RESET", target, f"Reset two-factor login for {target.display_name}")
    messages.success(request, _("Two-factor login reset for %(name)s.") % {"name": target.display_name})
    return redirect("two_factor_settings")
