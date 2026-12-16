from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.views import LoginView
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST
from django.utils.http import url_has_allowed_host_and_scheme
import pyotp

from django.utils import timezone

from apps.clients.models import Client
from datetime import timedelta

from apps.followups.models import FollowUp
from apps.geo.models import Division
from apps.performance.models import CommissionSettings, Sale, Target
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
from .models import LoginLockout, TwoFactorSettings, User, invalidate_user_sessions
from .two_factor import (
    consume_recovery_code, hash_recovery_codes, new_recovery_codes, new_secret,
    verify_code,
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


def division_performance(year, month):
    start, end = month_bounds(year, month)
    divisions = list(Division.objects.all())
    division_ids = [division.pk for division in divisions]
    metrics = {division_id: {
        "members": 0, "target": 0, "sales": 0, "deals": 0,
        "visits": 0, "new_clients": 0, "reports": 0,
    } for division_id in division_ids}

    for row in User.objects.filter(is_active=True, division_id__in=division_ids) \
            .values("division_id").annotate(total=Count("pk")):
        metrics[row["division_id"]]["members"] = row["total"]

    targets = Target.objects.filter(
        user__division_id__in=division_ids, year=year, month=month,
        metric=Target.Metric.REVENUE,
    ).values("user__division_id").annotate(total=Sum("value"))
    for row in targets:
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
    ).values("user__division_id").annotate(
        total=Sum(revenue_field), deals=Count("pk"),
    )
    for row in sales:
        values = metrics[row["user__division_id"]]
        values["sales"] = row["total"] or 0
        values["deals"] = row["deals"]

    visits = Visit.objects.filter(
        user__division_id__in=division_ids, check_out_at__isnull=False,
        check_in_at__date__gte=start, check_in_at__date__lt=end,
    ).values("user__division_id").annotate(total=Count("pk"))
    for row in visits:
        metrics[row["user__division_id"]]["visits"] = row["total"]

    clients = Client.objects.filter(
        owner__division_id__in=division_ids, created_at__date__gte=start, created_at__date__lt=end,
    ).values("owner__division_id").annotate(total=Count("pk"))
    for row in clients:
        metrics[row["owner__division_id"]]["new_clients"] = row["total"]

    reports = DailyReport.objects.filter(
        user__division_id__in=division_ids, date__gte=start, date__lt=end,
        status__in=(DailyReport.Status.SUBMITTED, DailyReport.Status.APPROVED),
    ).values("user__division_id").annotate(total=Count("pk"))
    for row in reports:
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


@login_required
def dashboard(request):
    me = request.user
    team = me.visible_users().exclude(pk=me.pk)
    counts = [(label, team.filter(role=value).count()) for value, label in User.Role.choices
              if value != User.Role.SUPER_ADMIN]
    today = timezone.localdate()
    division_rows = []
    ym = f"{today.year}-{today.month:02d}"
    if me.role == User.Role.SUPER_ADMIN:
        selected_month = parse_ym(request.GET.get("ym"))
        year, month = selected_month or (today.year, today.month)
        ym = f"{year}-{month:02d}"
        division_rows = division_performance(year, month)
    visits = me.scope(Visit.objects.all(), "user")
    attendance = attendance_for_users([me.pk], today)[me.pk]
    team_attendance = attendance_for_users(team.values_list("pk", flat=True), today)
    team_attendance_counts = {
        status: sum(1 for item in team_attendance.values() if item["status"] == status)
        for status in ("Present", "Late", "Absent", "Leave")
    }
    return render(request, "accounts/dashboard.html", {
        "counts": counts, "total": team.count(),
        "my_visits_today": Visit.objects.filter(user=me, check_in_at__date=today).count(),
        "team_visits_today": visits.filter(check_in_at__date=today).count(),
        "clients": me.scope(Client.objects.all(), "owner").count(),
        "open_visit": Visit.objects.filter(user=me, check_out_at__isnull=True).first(),
        "today_attendance": attendance,
        "team_attendance": team_attendance_counts,
        "division_rows": division_rows, "division_ym": ym,
        **work_summary(me, today)})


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
    return render(request, "accounts/profile.html", {"u": request.user, "form": form})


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
    form = UserCreateForm(request.POST or None, request.FILES or None, creator=request.user)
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


class ProtectedLoginView(LoginView):
    template_name = "accounts/login.html"
    redirect_authenticated_user = True
    authentication_form = ProtectedAuthenticationForm

    def form_valid(self, form):
        response = super().form_valid(form)
        user = form.get_user()
        if not user.must_change_password and (user.requires_two_factor or user.two_factor_enabled):
            self.request.session["two_factor_verified"] = False
            destination = self.get_success_url()
            if url_has_allowed_host_and_scheme(destination, allowed_hosts={self.request.get_host()}):
                self.request.session["two_factor_next"] = destination
            return redirect("two_factor_setup" if not user.two_factor_enabled else "two_factor_verify")
        return response


@login_required
def two_factor_setup(request):
    user = request.user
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
    if not request.user.totp_secret or request.user.two_factor_enabled:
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
